import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Download, FolderUp } from 'lucide-react'
import { useAuth } from '../auth'
import { request, timestamp } from '../lib'
import { useWorkspace } from '../workspaces'
import { ErrorNotice, Loading, Modal } from './ui'

type BackupStatus = { last_attempt_at: string | null; last_success_at: string | null; status: string | null; error_message: string | null }
type Preview = { sha256: string; created_at: string; source_workspace: string; source_workspace_id: string; target_workspace: string; policies: number; archived: number; family_heads: number; can_restore: boolean; reason: string | null; excluded: string[] }
type RegisterPreview = Preview & { fc_families: number; existing_policies: number; existing_archived: number; existing_family_heads: number; existing_changes: number; register_revision: string }

export default function RegisterBackupModal({ onClose, notify }: { onClose: () => void; notify: (value: string) => void }) {
  const { token } = useAuth()
  const { workspace } = useWorkspace()
  const cache = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const [selectionError, setSelectionError] = useState<Error | null>(null)
  const [confirmed, setConfirmed] = useState(false)
  const [replaceExisting, setReplaceExisting] = useState(false)
  const [restartCodes, setRestartCodes] = useState(true)
  const [confirmDeletion, setConfirmDeletion] = useState(false)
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
    return request<RegisterPreview>('/api/v1/register-backups/preview', token, { method: 'POST', body: data })
  }, onSuccess: () => { setConfirmed(false); setReplaceExisting(false); setRestartCodes(true) } })
  const restore = useMutation({ mutationFn: () => {
    const data = new FormData(); data.append('file', file!); data.append('expected_sha256', preview.data!.sha256); data.append('confirmation', replaceExisting ? 'REPLACE_EXISTING_REGISTER' : 'RESTORE_EMPTY_REGISTER')
    if (replaceExisting) { data.append('replace_existing', 'true'); data.append('expected_register_revision', preview.data!.register_revision) }
    data.append('restart_fc_codes', String(restartCodes))
    return request<{ restored_policies: number; restored_family_heads: number }>('/api/v1/register-backups/restore', token, { method: 'POST', body: data })
  }, retry: false, onSuccess: async result => {
    setConfirmDeletion(false)
    await cache.cancelQueries(); void cache.invalidateQueries()
    notify(`${result.restored_policies} policies and ${result.restored_family_heads} family heads restored.`)
  }, onError: () => { setConfirmDeletion(false); setConfirmed(false) } })
  const busy = preview.isPending || restore.isPending || download.isPending
  const canRestore = preview.data?.can_restore || replaceExisting && !!preview.data?.register_revision
  function choose(incoming: File | null) {
    preview.reset(); restore.reset(); setConfirmed(false); setReplaceExisting(false); setRestartCodes(true); setConfirmDeletion(false); setFile(null); setSelectionError(null)
    if (!incoming) return
    if (!incoming.name.toLowerCase().endsWith('.zip') || incoming.size > 16 * 1024 * 1024) {
      setSelectionError(new Error('Choose one PolicyAtlas backup ZIP, 16 MB or smaller.')); return
    }
    setFile(incoming)
  }
  return <Modal title="Policy register backups" description="Download your full register or review a backup ZIP to restore or replace register data." onClose={() => { if (!busy) onClose() }}>
    <div className="modal-body register-backup-body">
      <div className="warning-box"><strong>Register: {workspace?.name}</strong><p>Backups include every agency and archived policy, regardless of your current filters.</p></div>
      <section aria-label="Scheduled backup status"><h3>Scheduled Drive backup</h3>
        {status.isPending ? <Loading label="Checking backup status…" /> : status.error ? <ErrorNotice error={status.error} retry={() => void status.refetch()} /> : <>
          <p>Last successful backup: <strong>{status.data?.last_success_at ? timestamp(status.data.last_success_at) : 'No successful scheduled backup recorded yet.'}</strong></p>
          {status.data?.status === 'running' && <p role="status">Scheduled backup started {timestamp(status.data.last_attempt_at)}. Success is recorded only after the Drive upload is verified.</p>}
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
            <label className="backup-confirmation"><input type="checkbox" checked={restartCodes} disabled={busy} onChange={event => { setRestartCodes(event.target.checked); setConfirmed(false) }} />Restart FC Codes from FC00001</label>
            <p className="subtle">{restartCodes ? `${preview.data.fc_families} families will be renumbered in saved FC number order as FC00001, FC00002, …, including archived members. Family members and chosen heads stay together. The next new family will use FC${String(preview.data.fc_families + 1).padStart(5, '0')}.` : 'Saved FC Codes and numbering are preserved. All restored FC Codes use uppercase.'}</p>
            {!preview.data.can_restore && !!preview.data.register_revision && <>
              <label className="backup-confirmation"><input type="checkbox" checked={replaceExisting} disabled={busy} onChange={event => { setReplaceExisting(event.target.checked); setConfirmed(false) }} />Delete existing data before restoring</label>
              {replaceExisting && <p role="alert">This will permanently delete {preview.data.existing_policies} existing policies (including {preview.data.existing_archived} archived), {preview.data.existing_family_heads} chosen family heads and {preview.data.existing_changes} change history entries from {preview.data.target_workspace}, then restore this backup. Uploaded documents, import records and accounts stay in place.</p>}
            </>}
            {!canRestore && preview.data.reason ? <p role="alert">{preview.data.reason}</p> : canRestore && <label className="backup-confirmation"><input type="checkbox" checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)} />{replaceExisting ? 'I understand that the existing register data will be permanently replaced by this backup.' : 'Restore all backed-up policies and family settings into my empty register.'}</label>}
          </div>}
          {restore.error && <><ErrorNotice error={restore.error} /><p className="subtle">If the response was interrupted, refresh the register before retrying. Review the backup again to check whether restoration completed.</p></>}
        </>}
        {restore.isSuccess && <p role="status"><strong>Restore complete.</strong> {restore.data.restored_policies} policies and {restore.data.restored_family_heads} family heads restored.</p>}
      </section>
    </div>
    <div className="modal-footer"><button className="button" disabled={busy} onClick={onClose}>{restore.isSuccess ? 'Done' : 'Close'}</button>
      {!restore.isSuccess && <button className={`button ${replaceExisting ? 'button-danger' : 'button-primary'}`} disabled={!owner || busy || !file || !canRestore || !confirmed || restore.isError} onClick={() => replaceExisting ? setConfirmDeletion(true) : restore.mutate()}>{restore.isPending ? 'Restoring…' : 'Restore policy register'}</button>}
    </div>
    {confirmDeletion && preview.data && <Modal title="Delete existing data and restore backup?" description="The existing register data will be permanently deleted after you confirm." onClose={() => { if (!restore.isPending) setConfirmDeletion(false) }}>
      <div className="modal-body"><p role="alert">Delete <strong>{preview.data.existing_policies} existing policies</strong> (including {preview.data.existing_archived} archived), {preview.data.existing_family_heads} chosen family heads and {preview.data.existing_changes} change history entries from <strong>{preview.data.target_workspace}</strong>, then restore <strong>{preview.data.policies} policies</strong> from <strong>{file?.name}</strong>?</p>{restartCodes && <p>FC Codes will restart from FC00001. Family members and chosen heads stay together.</p>}<p className="subtle">This cannot be undone here. You can cancel and download the current register first. Uploaded documents, import records and accounts stay in place. If restoration fails, your current register is kept.</p></div>
      <div className="modal-footer"><button className="button" disabled={restore.isPending} onClick={() => setConfirmDeletion(false)}>Cancel</button><button className="button button-danger" disabled={restore.isPending} onClick={() => restore.mutate()}>{restore.isPending ? 'Restoring…' : 'Delete data and restore backup'}</button></div>
    </Modal>}
  </Modal>
}
