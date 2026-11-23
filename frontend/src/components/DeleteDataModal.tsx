import { useEffect, useState, type FormEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { Trash2 } from 'lucide-react'
import { useAuth } from '../auth'
import { json, request } from '../lib'
import { useWorkspace } from '../workspaces'
import { ErrorNotice, Loading, Modal } from './ui'

export type DeleteDataKind = 'files' | 'policies'
type DeleteResult = { deleted_files: number } | { deleted_policies: number }

export default function DeleteDataModal({ kind, onClose, onDeleted }: {
  kind: DeleteDataKind; onClose: () => void; onDeleted: (message: string) => void
}) {
  const { token } = useAuth()
  const { workspace, canWrite } = useWorkspace()
  const cache = useQueryClient()
  const files = kind === 'files'
  const label = files ? 'uploaded files' : 'policies'
  const phrase = files ? 'DELETE_ALL_FILES' : 'DELETE_ALL_POLICIES'
  const [confirmation, setConfirmation] = useState('')
  const count = useQuery({
    queryKey: ['delete-data-count', kind],
    queryFn: ({ signal }) => request<{ total: number }>(files
      ? '/api/v1/uploaded-files?limit=1'
      : '/api/v1/policies?include_archived=true&limit=1', token, { signal }),
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  })
  useEffect(() => { setConfirmation('') }, [count.dataUpdatedAt, count.data?.total])
  const deletion = useMutation({
    mutationFn: () => request<DeleteResult>(`/api/v1/maintenance/${kind}`, token, {
      method: 'DELETE', body: json({ confirmation: phrase, [files ? 'expected_file_count' : 'expected_policy_count']: count.data!.total }),
    }),
    retry: false,
    onSuccess: async result => {
      await cache.cancelQueries()
      void cache.invalidateQueries()
      const removed = 'deleted_files' in result ? result.deleted_files : result.deleted_policies
      onDeleted(`${removed} ${label} permanently deleted from this workspace.`)
    },
    onError: () => { setConfirmation(''); void cache.invalidateQueries({ predicate: query => query.queryKey[0] !== 'delete-data-count' }) },
  })
  const ready = canWrite && !!count.data?.total && !count.isFetching && !count.error && !deletion.isPending && !deletion.isError && confirmation === phrase
  function submit(event: FormEvent) { event.preventDefault(); if (ready) deletion.mutate() }
  async function refresh() { setConfirmation(''); deletion.reset(); await count.refetch() }
  function close() { if (!deletion.isPending) onClose() }
  return <Modal title={files ? 'Delete all uploaded files' : 'Delete all policies'} description="Permanently remove data from your current workspace." onClose={close}>
    <form onSubmit={submit}>
      <div className="modal-body delete-data-body">
        <div className="warning-box"><strong>Workspace: {workspace?.name ?? 'Current workspace'}</strong><p>This affects all agencies in this workspace, regardless of the current search or filters. It cannot be undone from the app.</p></div>
        {files ? <p className="subtle">Deletes every uploaded PDF or XLSX file, upload history entry, import, and extracted import row, including duplicates, failed uploads, and pending reviews. Saved policies and their change history remain, but links to the deleted source documents are removed.</p>
          : <p className="subtle">Deletes every policy, including archived policies, family-head selections, policy metadata, and policy change history. Uploaded files, upload history, and import reviews remain. FC Code numbering resets: the next new or reuploaded policy starts at FC001.</p>}
        {count.isPending ? <Loading label={`Counting all ${label}…`} /> : count.error ? <ErrorNotice error={count.error} retry={() => void refresh()} /> : <p className="delete-data-count" role="status"><strong>{count.data.total.toLocaleString('en-IN')}</strong> {label} will be deleted.{!count.data.total && ' There is nothing to delete.'}</p>}
        {deletion.error && <><ErrorNotice error={deletion.error} /><p className="subtle">Review the current count before trying again; the request may have completed even if its response was lost.{files && ' A failed file cleanup may already have removed some PDFs.'}</p></>}
        <button type="button" className="text-button" disabled={count.isFetching || deletion.isPending} onClick={() => void refresh()}>Refresh count and review again</button>
        <label className="field">Type {phrase} to confirm<input aria-label="Deletion confirmation" autoComplete="off" spellCheck={false} value={confirmation} disabled={!canWrite || !count.data?.total || count.isFetching || !!count.error || deletion.isPending || deletion.isError} onChange={e => setConfirmation(e.target.value)} /></label>
      </div>
      <div className="modal-footer"><button type="button" className="button" disabled={deletion.isPending} onClick={close}>Cancel</button><button type="submit" className="button button-danger" disabled={!ready}><Trash2 size={16} />{deletion.isPending ? 'Deleting…' : `Permanently delete ${label}`}</button></div>
    </form>
  </Modal>
}
