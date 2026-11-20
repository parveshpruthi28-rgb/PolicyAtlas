import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, FolderUp } from 'lucide-react'
import { useAuth } from '../auth'
import { request, timestamp } from '../lib'
import { useWorkspace } from '../workspaces'
import { ErrorNotice, Loading, Modal } from './ui'

type BackupStatus = { last_attempt_at: string | null; last_success_at: string | null; status: string | null; error_message: string | null }
type Preview = { sha256: string; created_at: string; source_workspace: string; source_workspace_id: string; target_workspace: string; policies: number; archived: number; family_heads: number; can_restore: boolean; reason: string | null; excluded: string[] }

export default function RegisterBackupModal({ onClose, notify }: { onClose: () => void; notify: (value: string) => void }) {
  const { token } = useAuth()
  const { workspace } = useWorkspace()
  const cache = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [selectionError, setSelectionError] = useState<Error | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const owner = workspace?.role === 'owner'
  const status = useQuery({ queryKey: ['register-backup-status'], queryFn: ({ signal }) => request<BackupStatus>('/api/v1/register-backups/status', token, { signal }), enabled: owner, retry: false })
  const download = useMutation({ mutationFn: async () => {
    const blob = await request<Blob>('/api/v1/register-backups/download', token)
    const url = URL.createObjectURL(blob)
    const link = document.createElement('a')
    link.href = url; link.download = `PolicyAtlas-register-${workspace!.id}-${new Date().toISOString().replace(/[:.]/g, '-')}.zip`
    link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000)
  }, onSuccess: () => notify('Policy register backup downloaded.') })
  const preview = useMutation({ mutationFn: () => {
    const data = new FormData(); data.append('file', file!)
    return request<Preview>('/api/v1/register-backups/preview', token, { method: 'POST', body: data })
  }, onSuccess: () => setConfirmed(false) })
  const restore = useMutation({ mutationFn: () => {
    const data = new FormData(); data.append('file', file!); data.append('expected_sha256', preview.data!.sha256); data.append('confirmation', 'RESTORE_EMPTY_REGISTER')
    return request<{ restored_policies: number; restored_family_heads: number }>('/api/v1/register-backups/restore', token, { method: 'POST', body: data })
  }, retry: false, onSuccess: async result => {
    await cache.cancelQueries(); void cache.invalidateQueries()
    notify(`${result.restored_policies} policies and ${result.restored_family_heads} family heads restored.`)
  }, onError: () => setConfirmed(false) })
  const busy = preview.isPending || restore.isPending || download.isPending
  function choose(incoming: File | null) {
    preview.reset(); restore.reset(); setConfirmed(false); setFile(null); setSelectionError(null)
    if (!incoming) return
    if (!incoming.name.toLowerCase().endsWith('.zip') || incoming.size > 16 * 1024 * 1024) {
      setSelectionError(new Error('Choose one PolicyAtlas backup ZIP, 16 MB or smaller.')); return
    }
    setFile(incoming)
  }
  return <Modal title="Policy register backups" description="Download your full register or restore a backup ZIP into an empty register." onClose={() => { if (!busy) onClose() }}>
    <div className="modal-body register-backup-body">
      <div className="warning-box"><strong>Register: {workspace?.name}</strong><p>Backups include every agency and archived policy, regardless of your current filters.</p></div>
      <section aria-label="Daily backup status"><h3>Daily Drive backup</h3>
        {status.isPending ? <Loading label="Checking backup status…" /> : status.error ? <ErrorNotice error={status.error} retry={() => void status.refetch()} /> : <>
          <p>Last successful backup: <strong>{status.data?.last_success_at ? timestamp(status.data.last_success_at) : 'No successful daily backup recorded yet.'}</strong></p>
          {status.data?.status === 'running' && <p role="status">Daily backup started {timestamp(status.data.last_attempt_at)}. Success is recorded only after the Drive upload is verified.</p>}
          {status.data?.error_message && <ErrorNotice error={new Error(status.data.error_message)} />}
        </>}
      </section>
      <section aria-label="Download backup"><h3>Download a backup now</h3><p className="subtle">Preserves policy values, FC Codes, family heads, statuses, commission flags and archived records. Keep the ZIP private: it contains personal policy data.</p>
        <button className="button" disabled={!owner || busy} onClick={() => download.mutate()}><Download size={16} />{download.isPending ? 'Preparing backup…' : 'Download policy backup (.zip)'}</button>
        {download.error && <ErrorNotice error={download.error} />}
      </section>
      <section aria-label="Restore backup"><h3>Restore a backup</h3><p className="subtle">Upload the ZIP directly without extracting it. Uploaded documents, import history, change history and accounts are excluded.</p>
        {!restore.isSuccess && <><label className="field">Choose backup ZIP<input type="file" aria-label="Choose backup ZIP" accept=".zip,application/zip" disabled={!owner || busy} onChange={event => choose(event.target.files?.[0] ?? null)} /></label>
          {selectionError && <ErrorNotice error={selectionError} />}
          <button className="button" disabled={!file || busy} onClick={() => { setConfirmed(false); restore.reset(); preview.mutate() }}><FolderUp size={16} />{preview.isPending ? 'Validating backup…' : 'Review backup'}</button>
          {preview.error && <ErrorNotice error={preview.error} />}
          {preview.data && <div className="warning-box" aria-label="Restore preview">
            <p><strong>{preview.data.policies} policies</strong> · {preview.data.archived} archived · {preview.data.family_heads} chosen family heads</p>
            <p>Backup from {preview.data.source_workspace} ({preview.data.source_workspace_id}), created {timestamp(preview.data.created_at)}.</p>
            <p>Restore into: <strong>{preview.data.target_workspace}</strong></p>
            {preview.data.reason ? <p role="alert">{preview.data.reason}</p> : <label className="backup-confirmation"><input type="checkbox" checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)} />Restore all backed-up policies and family settings into my empty register.</label>}
          </div>}
          {restore.error && <><ErrorNotice error={restore.error} /><p className="subtle">If the response was interrupted, refresh the register before retrying. Review the backup again to check whether restoration completed.</p></>}
        </>}
        {restore.isSuccess && <p role="status"><strong>Restore complete.</strong> {restore.data.restored_policies} policies and {restore.data.restored_family_heads} family heads restored.</p>}
      </section>
    </div>
    <div className="modal-footer"><button className="button" disabled={busy} onClick={onClose}>{restore.isSuccess ? 'Done' : 'Close'}</button>
      {!restore.isSuccess && <button className="button button-primary" disabled={!owner || busy || !file || !preview.data?.can_restore || !confirmed || restore.isError} onClick={() => restore.mutate()}>{restore.isPending ? 'Restoring…' : 'Restore policy register'}</button>}
    </div>
  </Modal>
}
