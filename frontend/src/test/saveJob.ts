import type { CommitResult, ImportSaveJob } from '../types'

export function completedSave(result: CommitResult & { id?: string; status?: string }): ImportSaveJob {
  const total = result.inserted + result.updated + result.unchanged + result.skipped
  return { id: 'save-job', import_id: 'test', status: 'succeeded', phase: 'complete', percent: 100,
    processed_rows: total, total_rows: total, elapsed_seconds: 1, eta_seconds: null, result, error: null }
}
