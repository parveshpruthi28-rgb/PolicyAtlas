import { useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ArchiveRestore, CheckCircle2, Cloud, Download, FileArchive, LoaderCircle } from 'lucide-react'
import { useAuth } from '../auth'
import { fileSize, request, timestamp } from '../lib'
import { useWorkspace } from '../workspaces'
import { ErrorNotice, Modal } from './ui'

type BackupStatus = { last_attempt_at: string | null; last_success_at: string | null; status: string | null; error_message: string | null }
type Preview = { sha256: string; created_at: string; source_workspace: string; source_workspace_id: string; target_workspace: string; policies: number; archived: number; family_heads: number; can_restore: boolean; reason: string | null; excluded: string[] }
type RegisterPreview = Preview & { fc_families: number; existing_policies: number; existing_archived: number; existing_family_heads: number; existing_changes: number; register_revision: string }

export default function RegisterBackupModal({ onClose, notify }: { onClose: () => void; notify: (value: string) => void }) {
  const { token } = useAuth()
  const { workspace } = useWorkspace()
  const cache = useQueryClient()
  const [file, setFile] = useState<File | null>(null)
  const fileInput = useRef<HTMLInputElement>(null)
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
  const scheduledRunning = status.data?.status === 'running'
  const scheduledFailed = !!status.data?.error_message || status.data?.status === 'failed'
  function choose(incoming: File | null) {
    preview.reset(); restore.reset(); setConfirmed(false); setReplaceExisting(false); setRestartCodes(true); setConfirmDeletion(false); setFile(null); setSelectionError(null)
    if (!incoming) return
    if (!incoming.name.toLowerCase().endsWith('.zip') || incoming.size > 16 * 1024 * 1024) {
      setSelectionError(new Error('Choose one PolicyAtlas backup ZIP, 16 MB or smaller.')); return
    }
    setFile(incoming)
  }
  return <Modal title="Policy register backups" description={`${workspace?.name ?? 'Your register'} · Backup and restore`} onClose={() => { if (!busy) onClose() }} fixedActions>
    <div className="modal-body register-backup-body">
      <section aria-label="Scheduled backup status" className="backup-scheduled">
        <div className="backup-scheduled-row">
          <Cloud size={19} aria-hidden="true" />
          <div><h3>Drive backup</h3>
            {status.isPending ? <p className="backup-checking" role="status"><LoaderCircle size={13} className="spin" aria-hidden="true" />Checking latest backup…</p> : !status.error && <p>{status.data?.last_success_at ? <>Last saved <strong>{timestamp(status.data.last_success_at)}</strong></> : 'No scheduled backup yet.'}</p>}
          </div>
          {!status.isPending && !status.error && <span className={`backup-status-pill${scheduledFailed ? ' backup-status-failed' : ''}${scheduledRunning ? ' backup-status-running' : ''}${!scheduledFailed && !scheduledRunning && !status.data?.last_success_at ? ' backup-status-empty' : ''}`}>{scheduledRunning ? 'In progress' : scheduledFailed ? 'Needs attention' : status.data?.last_success_at ? 'Saved' : 'Not backed up'}</span>}
        </div>
        {status.error && <ErrorNotice error={status.error} retry={() => void status.refetch()} />}
        {scheduledRunning && <p className="backup-scheduled-detail" role="status">Started {timestamp(status.data?.last_attempt_at ?? null)}</p>}
        {status.data?.error_message && <ErrorNotice error={new Error(status.data.error_message)} />}
      </section>
      <section aria-label="Download backup" className="backup-download-card">
        <div className="backup-card-heading"><span className="backup-card-icon"><Download size={19} aria-hidden="true" /></span><div><h3>Download backup</h3><p>Save your register as a ZIP</p></div></div>
        <button className="button" aria-label={download.isPending ? 'Preparing backup…' : 'Download policy backup (.zip)'} disabled={!owner || busy} onClick={() => download.mutate()}>{download.isPending && <LoaderCircle size={15} className="spin" aria-hidden="true" />}{download.isPending ? 'Preparing…' : 'Download ZIP'}</button>
        {download.error && <ErrorNotice error={download.error} />}
      </section>
      <section aria-label="Restore backup" className="backup-restore-card">
        <div className="backup-card-heading"><span className="backup-card-icon backup-restore-icon"><ArchiveRestore size={19} aria-hidden="true" /></span><div><h3>Restore from ZIP</h3><p>Choose a backup to review</p></div></div>
        {!restore.isSuccess && <>
          <input ref={fileInput} className="sr-only" tabIndex={-1} type="file" aria-label="Choose backup ZIP" accept=".zip,application/zip" disabled={!owner || busy} onChange={event => choose(event.target.files?.[0] ?? null)} />
          <div className="backup-file-picker">
            <span className="backup-file-icon"><FileArchive size={20} aria-hidden="true" /></span>
            <div className="backup-file-name"><strong title={file?.name}>{file?.name ?? 'Select a backup file'}</strong><span>{file ? fileSize(file.size) : 'ZIP · Up to 16 MB'}</span></div>
            <button type="button" className="button button-small" disabled={!owner || busy} onClick={() => fileInput.current?.click()}>{file ? 'Change file' : 'Choose ZIP'}</button>
          </div>
          {selectionError && <ErrorNotice error={selectionError} />}
          <button className="button backup-review-button" disabled={!file || busy} onClick={() => { setConfirmed(false); restore.reset(); preview.mutate() }}>{preview.isPending && <LoaderCircle size={15} className="spin" aria-hidden="true" />}{preview.isPending ? 'Validating backup…' : 'Review backup'}</button>
          {preview.error && <ErrorNotice error={preview.error} />}
          {preview.data && <div className="backup-restore-preview" aria-label="Restore preview">
            <div className="backup-preview-summary"><strong>{preview.data.policies} policies</strong><span>{preview.data.archived} archived · {preview.data.family_heads} chosen family heads</span></div>
            <p className="backup-preview-meta">{preview.data.source_workspace} · {timestamp(preview.data.created_at)}</p>
            <p className="backup-preview-target">Restore to <strong>{preview.data.target_workspace}</strong></p>
            <label className="backup-confirmation"><input type="checkbox" checked={restartCodes} disabled={busy} onChange={event => { setRestartCodes(event.target.checked); setConfirmed(false) }} />Restart FC Codes from FC00001</label>
            <p className="subtle">{restartCodes ? `${preview.data.fc_families} families will be renumbered; members and chosen heads stay together. The next new family will use FC${String(preview.data.fc_families + 1).padStart(5, '0')}.` : 'Saved FC Codes and numbering are preserved.'}</p>
            {!preview.data.can_restore && !!preview.data.register_revision && <>
              <label className="backup-confirmation"><input type="checkbox" checked={replaceExisting} disabled={busy} onChange={event => { setReplaceExisting(event.target.checked); setConfirmed(false) }} />Delete existing data before restoring</label>
              {replaceExisting && <p className="backup-replace-warning" role="alert">This will permanently delete {preview.data.existing_policies} existing policies (including {preview.data.existing_archived} archived), {preview.data.existing_family_heads} chosen family heads and {preview.data.existing_changes} change history entries from {preview.data.target_workspace}, then restore this backup. Uploaded documents, import records and accounts stay in place.</p>}
            </>}
            {!canRestore && preview.data.reason ? <p role="alert">{preview.data.reason}</p> : canRestore && <label className="backup-confirmation"><input type="checkbox" checked={confirmed} disabled={busy} onChange={event => setConfirmed(event.target.checked)} />{replaceExisting ? 'I understand that the existing register data will be permanently replaced by this backup.' : 'Restore all backed-up policies and family settings into my empty register.'}</label>}
          </div>}
          {restore.error && <><ErrorNotice error={restore.error} /><p className="subtle">If the response was interrupted, refresh the register before retrying. Review the backup again to check whether restoration completed.</p></>}
        </>}
        {restore.isSuccess && <div className="backup-restore-success" role="status"><CheckCircle2 size={22} aria-hidden="true" /><p><strong>Restore complete.</strong><span>{restore.data.restored_policies} policies and {restore.data.restored_family_heads} family heads restored.</span></p></div>}
      </section>
    </div>
    <div className="modal-footer backup-modal-footer"><button className="button" disabled={busy} onClick={onClose}>{restore.isSuccess ? 'Done' : 'Close'}</button>
      {!restore.isSuccess && preview.data && <button className={`button ${replaceExisting ? 'button-danger' : 'button-primary'}`} disabled={!owner || busy || !file || !canRestore || !confirmed || restore.isError} onClick={() => replaceExisting ? setConfirmDeletion(true) : restore.mutate()}>{restore.isPending ? 'Restoring…' : 'Restore policy register'}</button>}
    </div>
    {confirmDeletion && preview.data && <Modal title="Delete existing data and restore backup?" description="The existing register data will be permanently deleted after you confirm." onClose={() => { if (!restore.isPending) setConfirmDeletion(false) }}>
      <div className="modal-body"><p role="alert">Delete <strong>{preview.data.existing_policies} existing policies</strong> (including {preview.data.existing_archived} archived), {preview.data.existing_family_heads} chosen family heads and {preview.data.existing_changes} change history entries from <strong>{preview.data.target_workspace}</strong>, then restore <strong>{preview.data.policies} policies</strong> from <strong>{file?.name}</strong>?</p>{restartCodes && <p>FC Codes will restart from FC00001. Family members and chosen heads stay together.</p>}<p className="subtle">This cannot be undone here. You can cancel and download the current register first. Uploaded documents, import records and accounts stay in place. If restoration fails, your current register is kept.</p></div>
      <div className="modal-footer"><button className="button" disabled={restore.isPending} onClick={() => setConfirmDeletion(false)}>Cancel</button><button className="button button-danger" disabled={restore.isPending} onClick={() => restore.mutate()}>{restore.isPending ? 'Restoring…' : 'Delete data and restore backup'}</button></div>
    </Modal>}
  </Modal>
}
