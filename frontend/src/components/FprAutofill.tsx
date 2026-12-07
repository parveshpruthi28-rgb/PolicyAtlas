import { useRef } from 'react'
import { FileUp, LoaderCircle } from 'lucide-react'
import { useMutation } from '@tanstack/react-query'
import { useAuth } from '../auth'
import { request } from '../lib'
import type { ImportPreview, UploadedFile, Values } from '../types'
import { ErrorNotice } from './ui'
import { validateFiles } from './UploadModal'

export default function FprAutofill({ policyNumber, disabled, onBusy, onLoaded }: {
  policyNumber: string; disabled: boolean; onBusy: (busy: boolean) => void
  onLoaded: (id: string, values: Values, warnings: string[], rawDue: string) => void
}) {
  const { token } = useAuth()
  const fileInput = useRef<HTMLInputElement>(null)
  const upload = useMutation({ mutationFn: async (file: File) => {
    const error = validateFiles([file])
    if (error) throw new Error(error)
    onBusy(true)
    try {
      const body = new FormData(); body.append('files', file)
      const result = await request<{ files: UploadedFile[] }>('/api/v1/fpr-imports', token, { method: 'POST', body })
      const received = result.files[0]
      if (!received?.import_id || received.status === 'failed') throw new Error(received?.error_message || 'FPR could not be read.')
      const preview = await request<ImportPreview>(`/api/v1/imports/${received.import_id}`, token)
      const row = preview.rows[0]
      if (preview.document_type !== 'fpr' || preview.status !== 'preview' || preview.total_rows !== 1 || !row || row.errors.length) throw new Error('This receipt is not ready for a new policy. Review its upload history.')
      if (row.current_version !== null) throw new Error('This policy already exists. Use Update from FPR in workspace Actions to fill its missing details.')
      if (policyNumber.trim() && policyNumber !== row.values.policy_number) throw new Error('The FPR policy number differs from this form. Your form values were kept.')
      onLoaded(received.import_id, row.values, row.warnings, row.source_details?.fpr?.next_premium_due ?? '')
    } finally { onBusy(false) }
  } })
  return <section className="policy-receipt-upload" aria-label="Upload policy receipt"><div className="receipt-upload-icon"><FileUp size={24} /></div><div className="receipt-upload-copy"><strong>Start with a document</strong><p>First Premium Receipt · PDF</p></div><input ref={fileInput} className="visually-hidden-file" aria-label="FPR PDF" type="file" accept="application/pdf,.pdf" disabled={disabled || upload.isPending} tabIndex={-1} onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; if (file) upload.mutate(file) }} /><button type="button" className="button button-primary" disabled={disabled || upload.isPending} onClick={() => fileInput.current?.click()}>{upload.isPending ? <LoaderCircle size={16} className="spin" /> : <FileUp size={16} />}{upload.isPending ? 'Reading receipt…' : 'Upload receipt'}</button>{upload.isPending && <span className="receipt-upload-feedback" role="status">Reading FPR…</span>}{upload.error && <ErrorNotice error={upload.error} />}</section>
}
