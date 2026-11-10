import { useState } from 'react'
import { type LapseUnit, type LapsationSelection, lapsePeriodError } from '../lapsationPeriod'
import Policies from './Policies'

const presets = [{ months: 6, label: '6 months' }, { months: 12, label: '1 year' }, { months: 60, label: '5 years' }]

export default function Lapsation({ agency, notify }: { agency: string; notify: (message: string) => void }) {
  const [selection, setSelection] = useState<LapsationSelection>({ monthsAgo: 6, includeEarlier: false })
  const [draft, setDraft] = useState('6')
  const [unit, setUnit] = useState<LapseUnit>('months')
  const error = lapsePeriodError(draft, unit)

  function choosePeriod(months: number) {
    const years = months % 12 === 0
    setDraft(String(years ? months / 12 : months)); setUnit(years ? 'years' : 'months')
    setSelection(previous => ({ ...previous, monthsAgo: months }))
  }

  const controls = <div className="due-period-controls lapsation-controls">
    <div className="due-presets" role="group" aria-label="Lapse period presets">
      {presets.map(preset => <button key={preset.months} className={`button button-small ${selection.monthsAgo === preset.months ? 'is-active' : ''}`} aria-pressed={selection.monthsAgo === preset.months} onClick={() => choosePeriod(preset.months)}>{preset.label}</button>)}
    </div>
    <form className="due-custom-range" aria-label="Custom lapse period" onSubmit={event => {
      event.preventDefault()
      if (!error) setSelection(previous => ({ ...previous, monthsAgo: Number(draft) * (unit === 'years' ? 12 : 1) }))
    }}>
      <label className="field">Lapse period<input aria-label="Lapse period" type="number" min={unit === 'years' ? '1' : '6'} max={unit === 'years' ? '100' : '1200'} step="1" required value={draft} onChange={event => setDraft(event.target.value)} aria-describedby="lapsation-help" /></label>
      <label className="field">Unit<select aria-label="Lapse period unit" value={unit} onChange={event => setUnit(event.target.value as LapseUnit)}><option value="months">Months</option><option value="years">Years</option></select></label>
      <button type="submit" className="button button-primary button-small" disabled={!!error}>Apply period</button>
      <p id="lapsation-help" className="due-range-help">Minimum 6 months · Only Lapsed status · Calculated in India time</p>
      {error && <p className="due-range-error" role="alert">{error}</p>}
    </form>
    <div className="lapsation-match" role="group" aria-label="FUP month matching">
      <button className={`button button-small ${!selection.includeEarlier ? 'is-active' : ''}`} aria-pressed={!selection.includeEarlier} onClick={() => setSelection(previous => ({ ...previous, includeEarlier: false }))}>Exact month</button>
      <button className={`button button-small ${selection.includeEarlier ? 'is-active' : ''}`} aria-pressed={selection.includeEarlier} onClick={() => setSelection(previous => ({ ...previous, includeEarlier: true }))}>Target month and earlier</button>
    </div>
  </div>

  return <Policies agency={agency} creating={false} onCreatingChange={() => {}} onUpload={() => {}} notify={notify} lapsation={selection} periodControls={controls} />
}
