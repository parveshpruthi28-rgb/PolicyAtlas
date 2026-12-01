import { useEffect, useState } from 'react'
import type { ImportSaveJob } from '../types'

function duration(seconds: number) {
  return seconds < 60 ? `${seconds}s` : `${Math.floor(seconds / 60)}m ${seconds % 60}s`
}
const phases: Record<string, string> = {
  starting: 'Starting the save', queued: 'Waiting to start', validating: 'Validating your selections', checking: 'Checking current policy records',
  saving: 'Saving policies', committing: 'Finishing the save',
}

export default function ImportSaveProgress({ job }: { job?: ImportSaveJob }) {
  const [elapsed, setElapsed] = useState(job?.elapsed_seconds ?? 0)
  useEffect(() => {
    setElapsed(job?.elapsed_seconds ?? 0)
    const timer = window.setInterval(() => setElapsed(value => value + 1), 1000)
    return () => window.clearInterval(timer)
  }, [job?.elapsed_seconds])
  return <div className="import-save-progress">
    <div className="save-progress-heading"><strong>{phases[job?.phase ?? 'starting'] ?? 'Saving import'}</strong>{job && <strong>{job.percent}%</strong>}</div>
    <progress aria-label="Import save progress" value={job?.percent} max={100} />
    <p>{job?.phase === 'saving' ? `${job.processed_rows} of ${job.total_rows} rows processed · ` : ''}Elapsed {duration(elapsed)}{job?.eta_seconds != null ? ` · About ${duration(job.eta_seconds)} remaining` : job?.phase === 'committing' ? ' · Waiting for final confirmation' : ' · Estimating time remaining…'}</p>
    <p>{job ? 'You can close this window while saving continues in the background. Return through Uploaded files to check progress.' : 'Starting your import. You can close this window once saving starts.'}</p>
  </div>
}
