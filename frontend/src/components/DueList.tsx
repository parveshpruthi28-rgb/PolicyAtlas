import { useState } from 'react'
import { CalendarDays } from 'lucide-react'
import { maximumEndDate, monthRange, periodLabel, rangeError, type DueRange } from '../dueDates'
import Policies from './Policies'

export default function DueList({ agency, canWrite, notify }: { agency: string; canWrite: boolean; notify: (message: string) => void }) {
  const [range, setRange] = useState<DueRange>(() => monthRange())
  const [draft, setDraft] = useState(range)
  const [preset, setPreset] = useState<'current' | 'last' | 'custom'>('current')
  const [customOpen, setCustomOpen] = useState(false)
  const error = rangeError(draft)

  function chooseMonth(offset: number) {
    const selected = monthRange(offset)
    setRange(selected); setDraft(selected)
    setPreset(offset ? 'last' : 'current'); setCustomOpen(false)
  }

  const controls = <div className="due-period-controls">
    <div className="due-period-top"><div className="due-presets" role="group" aria-label="FUP date period">
      <button className={`button button-small ${preset === 'current' ? 'is-active' : ''}`} aria-pressed={preset === 'current'} onClick={() => chooseMonth(0)}>Current month</button>
      <button className={`button button-small ${preset === 'last' ? 'is-active' : ''}`} aria-pressed={preset === 'last'} onClick={() => chooseMonth(-1)}>Last month</button>
      <button className={`button button-small ${preset === 'custom' || customOpen ? 'is-active' : ''}`} aria-expanded={customOpen} onClick={() => setCustomOpen(!customOpen)}><CalendarDays size={15} />Custom dates</button>
    </div><p className="due-period-summary"><CalendarDays size={16} /><span>FUP dates: <strong>{periodLabel(range)}</strong></span></p></div>
    {customOpen && <form className="due-custom-range" aria-label="Custom FUP date range" onSubmit={event => {
      event.preventDefault()
      if (!error) { setRange({ ...draft }); setPreset('custom') }
    }}>
      <label className="field">From<input aria-label="FUP start date" type="date" required min="0001-01-01" max="9999-12-31" value={draft.from} onChange={event => setDraft(current => ({ ...current, from: event.target.value }))} aria-describedby="due-range-help" /></label>
      <label className="field">To<input aria-label="FUP end date" type="date" required min={draft.from || '0001-01-01'} max={maximumEndDate(draft.from) || '9999-12-31'} value={draft.to} onChange={event => setDraft(current => ({ ...current, to: event.target.value }))} aria-describedby="due-range-help" /></label>
      <button type="submit" className="button button-primary button-small" disabled={!!error}>Apply range</button>
      <p className="due-range-help" id="due-range-help">Both dates included · Maximum three calendar months</p>
      {error && <p className="due-range-error" role="alert">{error}</p>}
    </form>}
  </div>

  return <Policies agency={agency} canWrite={canWrite} creating={false} onCreatingChange={() => {}} onUpload={() => {}} notify={notify} dueRange={range} periodControls={controls} />
}
